Limitations
You can use the RESTAPI freely for your purposes, as long as you play fair. The main reason why you need to be logged in to get the resources is for us to track the load and possible abuse of the services. There is no hard limit here reqs/minute or similar, but we reserve the right to throttle a user if we notice an increased load beyond the expected.

Besides the fair user policy, one other limitation is the the maximum span of data you can get out from one request. For /dataRaw this is limited to one week, while for /avgData is one year.

Available resources
All the available resources are located below https://{cityName}.pulse.eco/rest

Sensors
GET https://{cityName}.pulse.eco/rest/sensor

Returns an array of all the available sensors.

GET https://{cityName}.pulse.eco/rest/sensor/{sensorId}

Returns the details only for the sensor with the passed sensorId

The structure of the object returned is:

{
  sensorId: String,     // The unique ID of the sensor.
  position: String,     // "Latidide longitute" GPS coordinates
  type: String,         // The type ID of the sensor
  description: String,  // Short decription / name 
  comments: String,     // Any other comments
  status: String        // The current status of the sensor
}
The type of a sensor can be:

"0" : MOEPP measurement station
"1" : SkopjePulse LoRaWAN based sensor, version 1
"2" : SkopjePulse WiFi based sensor, version 1
"3" : pulse.eco WiFi based sensor, version 2
"4" : pulse.eco LoRaWAN based sensor. version 2
"20001" : pengy device, version 1
"20002" : URAD Monitor device
"20003" : AirThings platform device
"20004" : sensor.community crowdsourced device
The status of a sensor can be:

"REQUESTED" : A user requested this location with a device ID, but not sending data yet
"ACTIVE" : The sensor is up and running properly
"ACTIVE_UNCONFIRMED" : The sensor is up and running properly but not yet confirmed by the community lead
"INACTIVE" : The sensor is registered but turned off and ignored
"NOT_CLAIMED"" : The sensor is registered, but so far not bound to an owner
"NOT_CLAIMED_UNCONFIRMED"" : The sensor is registered, but so far not bound to an owner nor confirmed by the community lead
"BANNED" : The sensor is manually removed from evidence in order to keep data sanity
Raw Data
GET https://{cityName}.pulse.eco/rest/dataRaw?sensorId={sensorId}&type={valueType}&from={fromDateTime}&to={toDateTime}

Returns a list of all the values received for valueType for the sensor with ID sensorId in the time period of fromDateTime to toDateTime.

GET https://{cityName}.pulse.eco/rest/dataRaw?sensorId={sensorId}&from={fromDateTime}&to={toDateTime}

Returns a list of all the values received regardless of the type for the sensor with ID sensorId in the time period of fromDateTime to toDateTime.

GET https://{cityName}.pulse.eco/rest/dataRaw?type={valueType}&from={fromDateTime}&to={toDateTime}

Returns a list of all the values received for valueType for all the sensors in the time period of fromDateTime to toDateTime.

The input parameters are:

sensorId : the unique ID of the sensor to filter data for
valueType : the type of data to returns values for. Can be one of the following: pm10, pm25, temperature, humidity, noise
fromDateTime, toDateTime : the time period to get data for.
The format of the passed date time is: YYYY-MM-DDTHH:mm:ssT, where T is the timezone offset, URI escaped

Example: 2017-03-15T02:00:00%2b01:00: March 15th 2017, 2 AM (timezone offset +1 hour i.e. CET). %2b is '+' sign URI escaped.

Example requests:

https://skopje.pulse.eco/rest/dataRaw?sensorId=1001&type=pm10&from=2017-03-15T02:00:00%2b01:00&to=2017-03-19T12:00:00%2b01:00 - returns all the PM10 values for the sensor with ID 1001 in the time period from March 15th 2017, 02:00 CET till March 19th 2017, 12:00 CET
https://skopje.pulse.eco/rest/dataRaw?sensorId=1001&from=2017-03-15T02:00:00%2b01:00&to=2017-03-19T12:00:00%2b01:00 - returns all the recorded values for the sensor with ID 1001 in the time period from March 15th 2017, 02:00 CET till March 19th 2017, 12:00 CET
https://skopje.pulse.eco/rest/dataRaw?type=pm10&from=2017-03-15T02:00:00%2b01:00&to=2017-03-19T12:00:00%2b01:00 - - returns all the PM10 values for all sensors in the time period from March 15th 2017, 02:00 CET till March 19th 2017, 12:00 CET
The structure of the objects returned is:

{
  sensorId: String,     // The unique ID of the sensor.
  position: String,     // "Latidide longitute" GPS coordinates
  stamp: String,        // Timestamp when the measurement was taken
  year: int,            // (optional) year where the measurement was taken.
  type: String,         // The type of the value taken
  value: String         // The actual value
}
Average Data
GET https://{cityName}.pulse.eco/rest/avgData/day?sensorId={sensorId}&type={valueType}&from={fromDateTime}&to={toDateTime}

Returns a list of all the calculated daily average values for valueType for the sensor with ID sensorId in the time period of fromDateTime to toDateTime.

GET https://{cityName}.pulse.eco/rest/avgData/week?sensorId={sensorId}&type={valueType}&from={fromDateTime}&to={toDateTime}

Returns a list of all the calculated weekly average values for valueType for the sensor with ID sensorId in the time period of fromDateTime to toDateTime.

GET https://{cityName}.pulse.eco/rest/avgData/month?sensorId={sensorId}&type={valueType}&from={fromDateTime}&to={toDateTime}

Returns a list of all the calculated monthly average values for valueType for the sensor with ID sensorId in the time period of fromDateTime to toDateTime.

The format of the passed parameters the objects returned are the same as in /dataRaw.

Notes:

pass -1 as sensorId in order to get the average data for the whole city instead
if there isn't enough raw data recorded for a sensor or city, there may not be average data for the corresponding time period
the time period for retrieving average data in one call is limited to one year
The timestamps for the average data records are:

daily: noon GMT of the target day
weekly: noon GMT of the Monday of the target week
montlhy: noon GMT of the 1st day of the target month
Latest Data
GET https://{cityName}.pulse.eco/rest/data24h

Returns ALL the data recorded for the past 24h sorted ascending by their timestamp.

The format of the the objects returned are the same as in /dataRaw.

GET https://{cityName}.pulse.eco/rest/current

Returns the last received data for each sensor per valid but not later than 2 hours.

This method should be used a shorthand for getting the in-the-moment situation.

The format of the the objects returned are the same as in /dataRaw.

GET https://{cityName}.pulse.eco/rest/overall

Returns the current average data for all sensors per value.

This method should be used a shorthand for getting the in-the-moment situation aggregated for the whole city for all available values.

The structure of the objects returned is:

{
  cityName: String,          // The name of the current city.
  value: Map<String,String>  // valueType -> value map for the averages for each value types
}
Example in Java with RestTemplate from Spring Boot:
Create a new project at http://start.spring.io/ with the Web dependency.

Add the SensorView view-model class:

public class SensorView {
  private String sensorId;
  private String position;
  private String comments;
  private String type;
  private String description;
  private String status;
  public SensorView(String sensorId,
      String position,
      String comments,
      String type,
      String description,
      String status) {
    this.sensorId = sensorId;
    this.position = position;
    this.comments = comments;
    this.type = type;
    this.description = description;
    this.status = status;
  }
  public SensorView() {
  }
  public String getSensorId() {
    return sensorId;
  }
  public void setSensorId(String sensorId) {
    this.sensorId = sensorId;
  }
  public String getPosition() {
    return position;
  }
  public void setPosition(String position) {
    this.position = position;
  }
  public String getComments() {
    return comments;
  }
  public void setComments(String comments) {
    this.comments = comments;
  }
  public String getType() {
    return type;
  }
  public void setType(String type) {
    this.type = type;
  }
  public String getDescription() {
    return description;
  }
  public void setDescription(String description) {
    this.description = description;
  }
  public String getStatus() {
    return status;
  }
  public void setStatus(String status) {
    this.status = status;
  }
}
Example data fetching procedure (replace userName and userPassword with valid user credentials):

import java.nio.charset.Charset;
import java.util.Arrays;
import java.util.List;
import org.springframework.http.HttpEntity;
import org.springframework.http.HttpHeaders;
import org.springframework.http.HttpMethod;
import org.springframework.web.client.RestTemplate;
public class DemoFetchApplication {
  public static void main(String[] args) {
    String plainCreds = "userName" + ":" + "userPassword";
    byte[] plainCredsBytes = plainCreds.getBytes(Charset.forName("UTF8"));
    byte[] base64CredsBytes = 
      org.apache.tomcat.util.codec.binary.Base64.encodeBase64(plainCredsBytes);
    String base64Creds = new String(base64CredsBytes, Charset.forName("UTF8"));
    //Create HTTP Header and RestTemplate object
    HttpHeaders headers = new HttpHeaders();
    headers.add("Authorization", "Basic " + base64Creds);
    RestTemplate restTemplate = new RestTemplate();
    HttpEntity requestEntity = new HttpEntity(headers);
    //Execute the request
    SensorView[] output = restTemplate.exchange("https://skopje.pulse.eco/rest/sensor", 
      HttpMethod.GET, requestEntity, SensorView[].class).getBody();
    //Printout the result
    List<SensorView> sensorList = Arrays.asList(output);
    sensorList.stream().forEach(e -> System.out.println(e.getDescription()));
  }
}